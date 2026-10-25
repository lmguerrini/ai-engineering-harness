# Mission Control — field-to-source contract

This document defines the field-to-source contract for the Mission Control views, including the authoritative readings, validation rules, freshness, and behavior for missing or invalid data.

## Transport and authority

`mission_control_server.py` composes the existing `live_dashboard.py` observer/handler. The base schema remains `rp-live-dashboard-1`; optional per-project `mission`, `coordination`, `git` readings are additive. One observer, one cache/loop, existing snapshot and SSE endpoints. No project writer, provider observer, dispatch engine, quota authority or second event store is introduced.

Sources are untrusted input validated by their owning readers. A transport `Live` badge describes the stream, not project freshness, progress validity, quota admission or successful engineering. REAL is startup default. DEMO is explicitly selected, immutable, public-safe and separate from REAL; generation fences reject old asynchronous callbacks and clear the previous mode's snapshot before new data arrives.

## REAL field matrix

Privacy defaults to **private** for project, worker, mission, quota and Git readings. No actual private readings are authorized for public screenshots. Public-safe screenshots must use the implemented app's explicit DEMO mode and receive separate publication review.

| Display / domain | Authoritative source and schema | Validated type / completeness | Observation and freshness | Denominator / missing or invalid behavior |
|---|---|---|---|---|
| Registry labels / project count | Explicit local registry, existing registry reader | Bounded validated id/name/tier/root; root is not a display authority for activity | Registry load verdict; snapshot observation is transport time | Registered count is not active projects; dropped/invalid projects invalidate global population summaries |
| Project state / reason | Owning `continuation.load` + `continuation.derive`, base snapshot | Derived state string + bounded reason, never stored-state inference | Record's own `updated_at`; FRESH/STALE/UNKNOWN independent of state | Refused record is UNKNOWN with refusal; not idle or zero |
| Capability / next action | Owning continuation declaration + first outstanding unblocked action | Bounded declared text; blocker coverage retained | Base record timestamp | Absent action is not authorization; no actuator exists |
| Work counts | Derived wait/actionable/blocker observations, base `work` | Nonnegative safe counts or null per component | Owning derivation and record age | Waits/items are not agents; incomplete totals cannot form measured composition charts |
| Legacy overview progress | `evidence.overview` or explicitly named anchored nofollow artifact | completed/required safe counts, valid label and nonzero denominator | Declared source/record context; never inferred from prose | Scope label mandatory; a repair subset is never release completion; zero with positive denominator stays zero |
| Named stages | `evidence.overview.stages` owning projection | Bounded id/title/status/dependency rows | Base source context | Stages do not establish a complete capability/task universe |
| Wall-clock ETA | Owning overview `eta_at` plus documented `eta_basis` | Timezone-bearing moment + basis | Source's declared forecast, not a measured future fact | Missing basis/date => unavailable; not conditional duration or release completion |
| Elapsed | Owning declared start/finish moments | Nonnegative validated duration | Caller observation clock for unfinished work | Future/invalid start, missing finish on completed worker => unavailable |
| Workers / observed identity | `evidence.workers` owning reader | AVAILABLE/PARTIAL/UNAVAILABLE, bounded unique rows/state counts | Each row's `updated_at`, not record rewrite time | Missing declaration unknown; explicit empty list known zero; requested provider/model never promoted to observed |
| Worker activity | Explicit validated state plus row freshness | running/queued/blocked/completed/paused/waiting/unknown | Per-worker timestamp and age | Stale running reading is not current activity; state remains distinct from age |
| Blockers / founder decisions | Owning declared blockers, kind/detail/blocks | Bounded declared rows; no fabricated decision ids/approvals | Owning record observation | Read-only inspection; unknown source not proof of zero global decisions |
| Recent activity | Native dated `reading written`, `wait declared`, `deadline passed` facts | Validated dated events, bounded history | Native record/wait timestamps; deadline event is arithmetic over declared limit | No guessed historical samples, completion events or trend from current state |
| Verification evidence | Existing bounded generic evidence rows | Escaped text; structured claims not parsed out of prose | Owner context | No passed-test/review percentage derived from free text; unknown structured totals remain unavailable |
| Native capacity windows | `capacity_record` + `resource_observation`, existing `runtime-pack-quota-1` normalization | Independent rows per actual window; finite native values/units and valid percentages only | Each observation's own timestamp/horizon; re-aged at read time | 5h/weekly separate; unavailable sibling never borrows freshness/denominator; allocation is not quota |
| Capacity authority refusal | Owning CAPACITY loader and native fallback boundary | Fallback only positively established absence, existing nofollow metadata rules | Preserved owner verdict | EACCES, FIFO, dangling link, quarantine and invalid data never become absence or fallback success |
| Dispatch eligibility / qualification | No general current qualified-admission join in this UI | Unobserved unless explicitly supplied by authorized source | Fresh quota alone does not establish dispatch authorization | Historical quota never admission; eight provider names are vocabulary, not connected/qualified status |
| Tokens / effort / billing cost / provider latency | No equivalent trustworthy REAL fields in base source | Unmeasured in REAL where unsupported | Never inferred from slots/model names or demo history | No invented cost, effort, token totals or dispatch statistics |
| Mission population | Cached owning `evidence.mission`, `rp-mission-1` | Schema/scope/population_id, complete flag, declared task count, bounded unique capability/task ids/dependencies/states | Mission's own timezone-bearing observed_at, freshness/age/provenance/classification | REFUSED/PARTIAL/unknown timestamp never measured as complete; no reread past owner refusal |
| Task acceptance | Explicit `accepted:true` plus compatible verified/completed state | Complete population, observed count matches declared count | Same mission source metadata | Not execution steps, reviews, gates or capabilities; known zero with declared positive scope stays zero |
| Global acceptance | Complete comparable nonoverlapping included mission populations | Every included project population valid; dropped/truncated project population withheld | Per-mission freshness, historical labelled | No surviving-subset aggregate over unknown/partial source; never RP release completion |
| Task execution | Declared completed/required execution pair | Safe integers, required positive, completed within bound | Mission declaration | Invalid/absent execution unmeasured; completed steps do not prove accepted task |
| Reviews / gates / dependencies | Explicit bounded task subrecords and dependency ids | Validated identities/state declarations, cycles/refusal semantics | Mission source | Not added to task denominator; no inferred approval or autonomous next action |
| Conditional ETA | Mission optional `{kind:conditional,low_seconds,high_seconds,basis}` | Finite nonnegative ordered bounds + basis | Same mission source moment | Conditional on gates clearing, not a wall-clock forecast; human wait not invented |
| Coordination mode / roles | Cached owning `evidence.coordination`, `rp-coordination-1` | Explicit role assignments; bounded unique ids and role vocabulary | Own observed_at/freshness/provenance/classification | No meta-coordinator inferred from historical Claude usage; unknown roles remain unobserved |
| Role distribution | Explicit assignments, observed state/freshness | Coordinators/workers/reviewers/transport distinct | Per coordination reading | No legacy worker-label inference; partial populations not current global totals |
| Model/provider/client/route | Explicit coordination identity fields | Bounded independent fields; unknown fields not guessed | Assignment source provenance | A client is not a provider; requested model not observed model; no orchestration implied |
| Git repository scope | Explicit `--git-config`, `rp-mission-control-git-1` | Authorized alias/project/path/ref only, bounded local whitelist | Observation timestamp, minimum60s cache refresh | No discovery, fetch, profile calendar, token permission or account scan |
| Local daily commit heatmap | Existing native `gitread.probe` sterile/no-child read boundary | Unique reachable commit objects, committed-at UTC, merges included, bounded history | Own observed_at and rolling365day window | Exact daily sum = scoped total; unavailable not zero; no writes to observed repository |
| Cached remote history | Explicit already-cached same-lineage ref only | Own history/window/total or independent unavailable fields | Cache observation does not prove current GitHub freshness; remote observation may be unknown | Not GitHub profile contributions; no network fetch. Unknown remote no zero heatmap |
| Ahead / behind | Comparable refs, common lineage + native reachable-object set counts | Independent nonnegative counts, never total subtraction | Same scoped local observation | Private/public rewritten histories excluded without authorized verified mapping; no mapping in this phase |
| Git branch / HEAD / last commit | Native local ref and structured last commit observation | Bounded explicit branch/commit identity and metadata | Local observation; remote separately observed | UI adapter must honor source type; any unrendered structured metadata remains a recorded gap, not a guessed string |
| Display preferences | Validated allowlist in browser localStorage | Monochrome variant/type/density/spacing/graphs/motion/timezone/rail | Presentation-only, local origin | Storage refusal falls back safely; no credentials, operational records, routing, billing, approvals or mode authority persisted |
| Display timezone | System by default; Europe/Rome and UTC are explicit preferences | Validated IANA selection | Presentation only: converts displayed timestamps; native Git day-count definition remains UTC | Does not change reset semantics, source instants or calendars' declared denominator |

## Run

```sh
python3 tools/mission_control_server.py --registry REGISTRY --port 8788
python3 tools/mission_control_server.py --registry REGISTRY --once
python3 tools/mission_control_server.py --registry REGISTRY --git-config CONFIG --port 8788
```

The server binds loopback only, validates Host, answers GET only and uses a fixed `/mc/` asset allowlist with anchored bounded nofollow reads. The existing legacy Dashboard remains available through its existing entry and is not replaced. No public GitHub token or new permission is required; remote telemetry remains unavailable when not safely configured.

The module includes focused tests and browser oracles for its documented interface and data-handling rules.
