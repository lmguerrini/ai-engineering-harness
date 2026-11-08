'use strict';
/* Mission Control — independent adversarial oracles against the ACTUAL modules.
 *
 * Run (from tools/tests):  node mission_control_ui_oracles.cjs
 * (pytest drives the same file through tools/tests/test_mission_control_ui.py)
 *
 * These controls are written from the frozen interface contract and documented review
 * findings, NOT from the implementation: every assertion names a rule the UI must hold —
 * deferred REAL fetches may never publish under DEMO, malformed project populations may
 * never be charted as a complete universe, declared synthetic evidence may never enter a
 * current REAL reading, active roles come only from observed active/running assignments with
 * a dateable source, Git ranges come from the observations themselves, and an unobserved
 * series is never a zero series. A failing control exits non-zero with the failing rule.
 */

const path = require('path');
const fs = require('fs');
const MC = process.env.MC_ORACLE_SOURCE_DIR || path.join(__dirname, '..', 'mission_control');

/* ------------------------------------------------------------- runner fragment -------
 * The verdict fragment is defined BEFORE the product modules load, because the observed
 * red lived exactly here (docs/ACCEPTANCE-RUNNER-COUNTEREXAMPLE.json): the runner waited
 * only native Promise microtasks, printed the summary, printed PASSED and exited 0 — and
 * only on the NEXT event-loop turn did the process-level unhandledRejection handler
 * increment `failures` and print FAIL, too late to change the verdict or the exit status.
 * A microtask-only flush can never observe that notification: Node emits
 * unhandledRejection AFTER the microtask queue drains, and the runner's own continuation
 * after the flush is itself a microtask in that queue. The verdict boundary below
 * therefore yields REAL event-loop turns (check phase, then timers phase) after the
 * microtask flush — a bounded, fixed number of turns: no wall-clock sleeps, no waiting
 * forever — and both process-level failure channels also force the exit status nonzero,
 * so a rejection can no longer be accounted "too late" in any direction. */

let failures = 0;
let checks = 0;
function ok(cond, rule) {
  checks++;
  if (cond) return true;
  failures++;
  console.error('FAIL: ' + rule);
  return false;
}
function eq(a, b, rule) { return ok(a === b, rule + ' (expected ' + JSON.stringify(b) + ', got ' + JSON.stringify(a) + ')'); }
function includes(hay, needle, rule) { return ok(typeof hay === 'string' && hay.includes(needle), rule + ' — missing "' + needle + '"'); }
function excludes(hay, needle, rule) { return ok(typeof hay === 'string' && !hay.includes(needle), rule + ' — must NOT contain "' + needle + '"'); }

/* Microtasks alone are NOT a completion boundary — the turn is. Each pass drains the
   microtask queue and then yields one real check-phase turn and one real timers-phase
   turn, which is where pending unhandledRejection work is delivered. */
const flushMicrotasks = async () => { for (let i = 0; i < 12; i++) await Promise.resolve(); };
const checkPhaseTurn = () => new Promise((resolve) => setImmediate(resolve));
const timersPhaseTurn = () => new Promise((resolve) => setTimeout(resolve, 0));
const SETTLE_TURNS = 3; /* bounded and deterministic: rejection work lands in the first turn */
async function settleBoundaryWork(turns) {
  for (let i = 0; i < turns; i++) {
    await flushMicrotasks();
    await checkPhaseTurn();   /* a real turn: pending rejections are accounted here */
    await timersPhaseTurn();  /* and once more through the timers phase */
  }
  await flushMicrotasks();
}

/* Both process-level failure channels are recorded AND fail the exit status, so a
   rejection that lands however late can never leave a false exit 0 behind it. */
process.on('unhandledRejection', (reason) => {
  failures++;
  process.exitCode = 1;
  console.error('FAIL: a control left an unhandled rejection: ' +
    (reason && reason.message ? reason.message : String(reason)));
});
process.on('uncaughtException', (err) => {
  failures++;
  process.exitCode = 1;
  console.error('FAIL: a control left an uncaught exception: ' +
    (err && err.message ? err.message : String(err)));
  process.exit(1); /* an uncaught exception has no recoverable continuation — fail closed now */
});

const CONTROLS = [];
const control = (fn) => CONTROLS.push(fn);

/* THE verdict path — one summary line, one verdict line, exit 0 only when failures is 0
   AFTER the boundary has settled. This single fragment serves the full suite at the
   bottom of the file and the isolated self-test below, so the regression exercises the
   real runner, not a copy of it. */
async function runSuite(suiteControls, verdict) {
  verdict = verdict || 'MISSION CONTROL ORACLES';
  for (const run of suiteControls) {
    try { await run(); }
    catch (e) {
      failures++;
      console.error('FAIL: the control crashed: ' + (e && e.message ? e.message : e));
    }
  }
  await settleBoundaryWork(SETTLE_TURNS); /* uncaught/rejected control work is accounted first … */
  console.log('checks: ' + checks + ', failures: ' + failures);
  if (failures) { console.error(verdict + ' FAILED'); process.exit(1); }
  console.log(verdict + ' PASSED');       /* … and only then may success be printed */
}

/* ------------------------------------------------ isolated runner-fragment self-test --
 * MC_ORACLE_SELF_TEST=late-rejection re-executes the counterexample against the REAL
 * fragment above with a single rejected-promise control — no product modules, no stubs.
 * MC_ORACLE_SELF_TEST=clean runs one accounted control through the same fragment, so a
 * red fragment run is never vacuously red. */
const SELF_TEST = process.env.MC_ORACLE_SELF_TEST || null;
if (SELF_TEST) {
  const suites = {
    clean: [async function cleanControl() { ok(true, 'the fragment runs its controls to the boundary'); }],
    'late-rejection': [async function syntheticLateRejectionControl() {
      /* Exactly the counterexample control: a promise rejected inside a control and left
         unhandled. Nothing product-related is involved or stubbed — only the fragment. */
      Promise.reject(new Error('synthetic late rejection control'));
    }],
  };
  if (!suites[SELF_TEST]) { console.error('unknown MC_ORACLE_SELF_TEST=' + SELF_TEST); process.exit(2); }
  runSuite(suites[SELF_TEST]).catch((err) => {
    console.error('FAIL: the oracle runner itself crashed: ' + (err && err.stack ? err.stack : err));
    process.exit(1);
  });
  return; /* the full product suite below is not part of the isolated fragment run */
}

/* The modules are browser-global IIFEs; in Node they attach to globalThis. */
require(path.join(MC, 'domain.js'));
require(path.join(MC, 'fixture.js'));
require(path.join(MC, 'telemetry.js'));
require(path.join(MC, 'components.js'));
require(path.join(MC, 'pages.js'));
require(path.join(MC, 'app.js')); /* headless: exposes MCApp without starting it */

const D = globalThis.MCDomain;
const C = globalThis.MCComponents;
const P = globalThis.MCPages;
const T = globalThis.MCTelemetry;
const F = globalThis.MCFixture;

/* ------------------------------------------------------------------ fixtures ---------- */

const NOW = Date.parse('2026-10-22T10:00:00+00:00');

function missionEnvelope(over) {
  const t = (id, state, accepted) => ({
    id, title: id, state, accepted: !!accepted,
    execution: { completed: 1, required: 2 }, workers: [], reviews: [], gates: [], dependencies: [],
  });
  return Object.assign({
    availability: 'AVAILABLE', reason: null,
    schema: 'rp-mission-1', scope: 'UI finish', population_id: 'ns-a',
    complete: true, declared_tasks: 4, observed_tasks: 4, accepted_tasks: 2, acceptance_measured: true,
    observed_at: '2026-10-22T09:00:00+00:00', freshness: 'FRESH', age_seconds: 600,
    classification: 'private', provenance: 'continuation.evidence.mission',
    capabilities: [
      { id: 'C1', title: 'First', dependencies: [], tasks: [t('T1', 'verified', true), t('T2', 'completed', true)] },
      { id: 'C2', title: 'Second', dependencies: ['C1'], tasks: [t('T3', 'running', false), t('T4', 'queued', false)] },
    ],
    eta: { kind: 'conditional', low_seconds: 1800, high_seconds: 5400, basis: 'remaining declared work' },
  }, over || {});
}
function coordinationEnvelope(over) {
  const a = (id, role, state) => ({ id, role, provider: 'Vendor', model: 'alias', model_version: null, client: 'CLI', route: 'codex', state, task: null });
  return Object.assign({
    availability: 'AVAILABLE', reason: null,
    schema: 'rp-coordination-1', mode: 'delegated economy',
    observed_at: '2026-10-22T09:30:00+00:00', freshness: 'FRESH', age_seconds: 300,
    classification: 'private', provenance: 'continuation.evidence.coordination',
    assignments: [
      a('w1', 'implementation_worker', 'active'),
      a('w2', 'implementation_worker', 'completed'),
      a('c0', 'operational_coordinator', 'running'),
      a('r1', 'independent_reviewer', 'paused'),
      a('t0', 'transport_client', 'standby'),
    ],
    handoffs: [],
  }, over || {});
}
/* Backend-shaped git reading, exactly as tools/mission_control_git.py emits it:
   daily arrays carry only days WITH commits (absent days are zeros inside the observed
   365-day window the observation clock defines); remote may be null independently. */
function gitEnvelope(over) {
  const daily = [
    { date: '2026-10-20', count: 2 }, { date: '2026-10-21', count: 3 }, { date: '2026-10-22', count: 1 },
  ];
  return Object.assign({
    availability: 'AVAILABLE', reason: null,
    observed_at: '2026-10-22T08:00:00+00:00', freshness: 'FRESH', age_seconds: 7200,
    scope: 'repo · main · rolling 365d committed-at UTC', classification: 'private',
    provenance: 'git.readonly',
    local: { daily, total: 6, last_commit: '2026-10-22T07:59:00+00:00', branch: 'main', head: 'aaa1111' },
    remote: null, comparable: false, ahead: null, behind: null,
  }, over || {});
}
function projectRow(id, over) {
  return Object.assign({
    id, name: id === 'xss' ? '<script>alert(1)</script> Project' : 'Project ' + id, tier: 'active',
    state: 'ACTIONABLE_WORK_READY', state_reason: 'declared work is ready', capability: 'C1',
    next_action: 'continue', source_updated_at: '2026-10-22T09:00:00+00:00', freshness: 'FRESH', age_seconds: 600,
    progress: { completed: 2, required: 4, label: 'overview stages' }, eta: null, elapsed_seconds: 3600,
    work: { active: 9, queued: 2, blocked: 0, completed: 1 },
    workers: { availability: 'AVAILABLE', rows: [], counts: { running: 3, queued: 1, blocked: 0, completed: 1, paused: 0, waiting: 0, unknown: 0 } },
    blockers: [], tasks: [], events: [], verification: [], resources: [], warnings: [],
    mission: missionEnvelope(), coordination: coordinationEnvelope(), git: gitEnvelope(),
  }, over || {});
}
function snapshotBody(projects, over) {
  return Object.assign({
    schema: 'rp-live-dashboard-1', observed_at: '2026-10-22T10:00:00+00:00', revision: 'rev-1', warnings: [],
    projects: projects || [projectRow('p1')],
  }, over || {});
}

/* ------------------------------------------------------- fake transport collaborators -- */

class FakeEventSource {
  constructor(url) { this.url = url; this.readyState = 0; this.listeners = {}; FakeEventSource.instances.push(this); }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  close() { this.readyState = 3; this.closed = true; }
  emit(type, ev) { for (const fn of this.listeners[type] || []) fn(ev || { }); }
}
FakeEventSource.CLOSED = 3;
FakeEventSource.instances = [];

function deferredResponse(text) {
  let resolveP, rejectP;
  const promise = new Promise((res, rej) => { resolveP = res; rejectP = rej; });
  return {
    promise,
    deliver: () => resolveP({ ok: true, status: 200, text: () => Promise.resolve(text) }),
    fail: (err) => rejectP(err || new Error('network refused')),
  };
}
/* The controller resolves fetch/text continuations on microtasks; a control must let the
   queue drain before asserting what was published — so every transport control is ASYNC
   and awaits flush() after each delivery. (This microtask flush is for the CONTROLS'
   assertions only; the runner's own verdict boundary is settleBoundaryWork above, which
   additionally yields real event-loop turns so unhandled rejections cannot arrive after
   the verdict.) */
const flush = async () => { for (let i = 0; i < 12; i++) await Promise.resolve(); };
/* One deferred answer per fetch CALL: a real transport answers each request, so the one
   fetch a controller generation issues is driven per invocation — a retired generation's
   late answer can then arrive beside the current generation's own instead of several
   generations aliasing the same pending promise. */
function sequencedFetch(frames) {
  const answers = frames.map((text) => deferredResponse(text));
  let calls = 0;
  const fetch = () => answers[Math.min(calls++, answers.length - 1)].promise;
  fetch.answer = (i) => answers[i];
  return fetch;
}
function fakeTimers() {
  const pending = [];
  return {
    setTimeout: (fn, ms) => { pending.push({ fn, ms }); return pending.length; },
    clearTimeout: (id) => { if (pending[id - 1]) pending[id - 1].fired = true; },
    runNext: () => { const next = pending.find((t) => !t.fired && !t.done); if (next) { next.done = true; next.fn(); return true; } return false; },
  };
}
function makeController(opts) {
  const seen = { snapshots: [], transports: [], quality: [] };
  const controller = T.create(Object.assign({
    fetch: () => { throw new Error('fetch must not be called by this control'); },
    eventSource: class { constructor() { throw new Error('EventSource must not be opened by this control'); } },
    timers: fakeTimers(),
    now: () => NOW,
    onSnapshot: (s) => seen.snapshots.push(s),
    onTransport: (state, label, detail) => seen.transports.push({ state, label, detail }),
    onQuality: (n) => seen.quality.push(n),
  }, opts || {}));
  return { controller, seen };
}
const frame = (rev, projects) => JSON.stringify(snapshotBody(projects, { revision: rev }));

/* ============================================================ control 1: mode race ---- */

control(async function deferredRealFetchUnderDemo() {
  FakeEventSource.instances = [];
  const realFrame = frame('real-1', [projectRow('real-only-proj')]);
  const deferred = deferredResponse(realFrame);
  const { controller, seen } = makeController({ mode: 'real', fetch: () => deferred.promise });
  controller.start();
  controller.setMode('demo'); /* switch while the REAL fetch is pending */
  deferred.deliver();         /* the stale REAL response resolves NOW, under DEMO */
  await flush();              /* let the retired generation's continuation run and be dropped */

  eq(controller.mode(), 'demo', 'controller reports demo after the switch');
  ok(seen.snapshots.every((s) => s == null || s.projects.every((p) => p.id !== 'real-only-proj')),
    'a deferred REAL response must never publish REAL data under DEMO');
  ok(FakeEventSource.instances.length === 0, 'a deferred REAL response must not open an EventSource under DEMO');
  eq(controller.stats.eventSourcesOpened, 0, 'no stream may be opened by a stale REAL fetch');
  ok(controller.stats.staleCallbacksDropped >= 1, 'the stale REAL continuation is counted as dropped');
  ok(controller.snapshot() != null && controller.snapshot().projects.every((p) => p.id !== 'real-only-proj'),
    'the retained snapshot is the fixture, never the late REAL frame');
  const demoTransports = seen.transports.filter((t) => t.state === 'demo');
  ok(demoTransports.length === 1, 'DEMO transport is announced exactly once');
  excludes(seen.transports.map((t) => t.state).join(','), 'live', 'no live transport may be claimed by a dropped REAL fetch');
  controller.dispose();
});

control(async function outOfOrderResponses() {
  FakeEventSource.instances = [];
  /* one answer per fetch call: the controller only ever has one fetch in flight, and the
     retired generation's late answer no longer aliases the current generation's promise */
  const fetch = sequencedFetch([frame('old-rev', [projectRow('p-old')]), frame('new-rev', [projectRow('p-new')])]);
  const { controller, seen } = makeController({ mode: 'real', fetch, eventSource: FakeEventSource });
  controller.start();         /* generation 1 issues its fetch */
  await flush();              /* the fetch is genuinely in flight before the race begins */
  controller.retry();         /* retires generation 1; its in-flight answer becomes late */
  await flush();              /* generation 2 issues its OWN fetch */
  fetch.answer(0).deliver();  /* generation 1's answer arrives out of order */
  await flush();
  ok(seen.snapshots.every((s) => !s || !s.projects.some((p) => p.id === 'p-old')),
    'an out-of-order response from a retired generation publishes nothing');
  ok(controller.stats.staleCallbacksDropped >= 1, 'out-of-order responses are dropped, not merged');
  fetch.answer(1).deliver();  /* the CURRENT generation's own answer is still accepted */
  await flush();
  ok(seen.snapshots.some((s) => s && s.projects.some((p) => p.id === 'p-new')),
    'the current generation\'s own response still publishes — the fence drops generations, not data');
  controller.dispose();
});

control(async function disposeStartRetryLifecycle() {
  FakeEventSource.instances = [];
  /* ONE controller through the whole lifecycle: dispose/start cycles are generations of
     the SAME controller, not extra parallel controllers the harness spun up beside it. */
  const fetch = sequencedFetch([frame('r1'), frame('r2')]);
  const { controller, seen } = makeController({ mode: 'real', fetch, eventSource: FakeEventSource });
  controller.start();
  await flush();              /* generation 1's fetch is genuinely in flight now */
  controller.dispose();
  fetch.answer(0).deliver();  /* its answer arrives after dispose */
  await flush();
  ok(seen.snapshots.length === 0, 'a response delivered after dispose publishes nothing');
  controller.start();         /* start() mints a fresh generation of the same controller */
  fetch.answer(1).deliver();
  await flush();
  ok(controller.stats.fetches >= 2, 'start() after dispose performs its own fetch');
  ok(seen.snapshots.some((s) => s && s.revision === 'r2'), 'the restarted controller accepts its own frame');
  eq(controller.stats.eventSourcesOpened, 1, 'the restarted controller holds exactly one stream');
  const es = FakeEventSource.instances[FakeEventSource.instances.length - 1];
  ok(es && !es.closed, 'the live stream of the current generation stays open');
  controller.dispose();
  ok(es.closed, 'dispose closes the one stream');
  es.emit('snapshot', { data: frame('r3') });
  eq(seen.snapshots.filter((s) => s && s.revision === 'r3').length, 0,
    'a closed stream\'s late frame is refused');
});

control(async function oneSubscriptionAcrossFramesAndSwitches() {
  FakeEventSource.instances = [];
  const fetch = sequencedFetch([frame('r1'), frame('r9')]);
  const timers = fakeTimers();
  const { controller } = makeController({ mode: 'real', fetch, eventSource: FakeEventSource, timers });
  controller.start();
  fetch.answer(0).deliver();
  await flush();
  const es = FakeEventSource.instances[0];
  ok(es && !es.closed, 'exactly one stream after connect');
  for (let i = 2; i <= 6; i++) es.emit('snapshot', { data: frame('r' + i) });
  eq(controller.stats.eventSourcesOpened, 1, 'many SSE frames never open a second subscription');
  eq(controller.stats.framesAccepted, 6, 'every valid frame is accepted (1 HTTP + 5 events)');
  controller.setMode('demo');
  ok(es.closed, 'a mode switch closes the old stream');
  eq(controller.stats.eventSourcesOpened, 1, 'DEMO opens no stream');
  controller.setMode('real');
  fetch.answer(1).deliver();  /* the new generation fetches through the same collaborator */
  await flush();
  ok(controller.stats.fetches >= 2, 'switching back to REAL performs its own fetch');
  eq(controller.stats.eventSourcesOpened, 2, 'the new REAL generation opens exactly one new stream');
  const es4 = FakeEventSource.instances[FakeEventSource.instances.length - 1];
  ok(es4 && !es4.closed, 'the new REAL generation has exactly one open stream');
  ok(FakeEventSource.instances.filter((x) => !x.closed).length === 1, 'at most one open EventSource exists at any moment');
  controller.dispose();
});

control(async function repeatedModeSwitchesWithPendingFetches() {
  FakeEventSource.instances = [];
  const pending = [deferredResponse(frame('a')), deferredResponse(frame('b')), deferredResponse(frame('c'))];
  let calls = 0;
  const { controller, seen } = makeController({
    mode: 'real',
    fetch: () => pending[Math.min(calls++, pending.length - 1)].promise,
    eventSource: FakeEventSource,
  });
  controller.start();
  await flush();              /* REAL generation 1's fetch ('a') is in flight */
  controller.setMode('demo');
  controller.setMode('real');
  await flush();              /* REAL generation 3's fetch ('b') is in flight too */
  controller.setMode('demo');
  pending.forEach((p) => p.deliver());
  await flush();              /* every retired generation's continuation resolves and dies */
  eq(controller.mode(), 'demo', 'final mode after repeated switches is DEMO');
  ok(seen.snapshots.every((s) => !s || !['a', 'b', 'c'].includes(s.revision)),
    'no frame from any retired REAL generation is published across repeated switches');
  ok(controller.snapshot() && !['a', 'b', 'c'].includes(controller.snapshot().revision),
    'the retained snapshot is the fixture, never a retired REAL frame');
  ok(FakeEventSource.instances.every((x) => x.closed), 'every stream any retired generation opened is closed');
  controller.dispose();
});

control(async function demoNeverTouchesNetwork() {
  FakeEventSource.instances = [];
  const { controller, seen } = makeController({ mode: 'demo' });
  controller.start();
  await flush();
  eq(controller.stats.fetches, 0, 'DEMO performs no fetch');
  eq(controller.stats.eventSourcesOpened, 0, 'DEMO opens no EventSource');
  ok(seen.snapshots.some((s) => s && s.projects.length > 0), 'DEMO renders its frozen fixture through the same validation path');
  eq(seen.transports[seen.transports.length - 1] && seen.transports[seen.transports.length - 1].state, 'demo', 'DEMO transport state is demo');
  controller.dispose();
});

control(async function aFailedFetchIsOfflineNeverSilentAndRetries() {
  FakeEventSource.instances = [];
  const fetch = sequencedFetch([null, frame('back')]); /* the first answer is a rejection */
  const { controller, seen } = makeController({ mode: 'real', fetch, eventSource: FakeEventSource });
  controller.start();
  fetch.answer(0).fail(new Error('connection refused'));
  await flush();              /* the rejection must be consumed by the controller itself */
  eq(seen.snapshots.length, 0, 'a failed REAL fetch publishes nothing');
  ok(controller.snapshot() == null, 'no snapshot is retained from a refused fetch');
  ok(seen.transports.some((t) => t.state === 'offline'),
    'a failed fetch reports offline, never a silent success');
  controller.retry();         /* retry mints a fresh generation through the same controller */
  fetch.answer(1).deliver();
  await flush();
  ok(seen.snapshots.some((s) => s && s.revision === 'back'), 'retry recovers on the next generation');
  controller.dispose();
});

/* ============================ control: the verdict boundary (counterexample regression) */

control(async function aLateUnhandledRejectionCannotPassTheVerdict() {
  /* Regression against docs/ACCEPTANCE-RUNNER-COUNTEREXAMPLE.json. The observed red was
     this file's own runner fragment: microtask-only waiting, PASSED + exit 0, and the
     unhandledRejection FAIL printed one event-loop turn too late. The counterexample is
     re-executed here against the REAL fragment in an isolated Node child — one
     rejected-promise control, no product stubs — and must now fail closed: nonzero exit,
     no PASSED, the rejection accounted in the one summary. The clean run through the
     SAME fragment proves the negative case is not vacuous: one summary, one PASSED, 0. */
  const { execFile } = require('child_process');
  const runFragment = (mode) => new Promise((resolve) => {
    execFile(process.execPath, [__filename], {
      timeout: 30000, /* bounded: a fragment run never waits forever */
      env: Object.assign({}, process.env, { MC_ORACLE_SELF_TEST: mode }),
    }, (error, stdout, stderr) => resolve({
      error, stdout: String(stdout || ''), stderr: String(stderr || ''),
    }));
  });
  const exitOf = (r) => (!r.error ? 0 : (typeof r.error.code === 'number' ? r.error.code : 'killed'));
  const oneSummary = (s) => (String(s).match(/checks: \d+, failures: \d+/g) || []).length;

  const late = await runFragment('late-rejection');
  ok(exitOf(late) !== 0, 'a late unhandled rejection exits nonzero, never 0 (observed exit ' + exitOf(late) + ')');
  excludes(late.stdout, 'PASSED', 'a late unhandled rejection never prints PASSED');
  excludes(late.stdout, 'checks: 0, failures: 0', 'the counterexample summary (failures 0) can no longer be printed');
  includes(late.stderr, 'synthetic late rejection control', 'the late rejection is reported, never suppressed');
  includes(late.stderr, 'MISSION CONTROL ORACLES FAILED', 'the rejected control\'s verdict is FAILED');
  eq(oneSummary(late.stdout), 1, 'exactly one summary line is printed for the rejected run');
  const counted = /failures: (\d+)/.exec(late.stdout);
  ok(!!counted && parseInt(counted[1], 10) >= 1, 'the rejected run\'s summary counts the rejection as a failure');

  const clean = await runFragment('clean');
  eq(exitOf(clean), 0, 'the same fragment with no rejection exits 0 — the negative case is not vacuous');
  eq(oneSummary(clean.stdout), 1, 'a successful run prints exactly one summary');
  eq((String(clean.stdout).match(/MISSION CONTROL ORACLES PASSED/g) || []).length, 1, 'a successful run prints exactly one PASSED');
  excludes(clean.stderr, 'FAIL', 'a clean fragment run prints no FAIL');
});

/* ================================================ control 2: partial populations ----- */

(function malformedRowsNeverChartACompleteUniverse() {
  const v = D.validateSnapshot(snapshotBody([projectRow('ok1'), null]), NOW);
  ok(v.ok, 'a snapshot with one valid and one unreadable row is still a snapshot');
  eq(v.snapshot.populationComplete, false, 'an unreadable project row marks the population PARTIAL');
  eq(v.snapshot.droppedProjects, 1, 'the dropped row is counted, not silently skipped');
  const ma = D.missionAcceptance(v.snapshot.projects, { populationPartial: !v.snapshot.populationComplete, dropped: v.snapshot.droppedProjects });
  eq(ma.known, false, 'no global acceptance over a partial project universe');
  includes(ma.reason, 'partial', 'the refusal names the partial population');
  const page = P.overview({ snapshot: v.snapshot, mode: 'real', prefs: D.validatePrefs(null), state: { query: '', gitScope: 'all' }, project: v.snapshot.projects[0] });
  includes(page, 'Mission acceptance unmeasured', 'overview refuses the global ring for a partial universe');
  ok(!/"[0-9]+ of [0-9]+; [0-9]+ percent"/.test(page) || !page.includes('Mission task acceptance — '), 'no measured global percentage is drawn');
})();

/* Presentation claims stay tied to the validated REAL readings. */
(function overviewWorkCountsNameTheirReportingProjects() {
  const v = D.validateSnapshot(snapshotBody([
    projectRow('reported', { name: 'Reported project', work: { active: 0, queued: 0, blocked: 2, completed: 0 } }),
    projectRow('missing', { name: 'Missing project', work: { active: null, queued: null, blocked: null, completed: null } }),
    null,
  ]), NOW);
  ok(v.ok, 'the scoped work fixture validates');
  const page = P.overview({ snapshot: v.snapshot, mode: 'real', prefs: D.validatePrefs(null), state: {}, project: v.snapshot.projects[0] });
  includes(page, '0 running · 0 queued · 2 blocked — across 1 of 2 projects that report work', 'counts disclose the reporting subset');
  includes(page, 'work not reported: Missing project', 'unknown project is named instead of counted as zero');
  includes(page, '<h2>UNKNOWN</h2>', 'the incomplete global population stays UNKNOWN');
})();

(function duplicateProjectIdsStayPartial() {
  const v = D.validateSnapshot(snapshotBody([projectRow('dup'), projectRow('dup')]), NOW);
  ok(v.ok, 'a duplicate id does not destroy the whole snapshot');
  eq(v.snapshot.populationComplete, false, 'a duplicate id marks the population PARTIAL');
  eq(D.missionAcceptance(v.snapshot.projects, { populationPartial: !v.snapshot.populationComplete, dropped: v.snapshot.droppedProjects }).known, false,
    'duplicates refuse the global aggregate');
})();

(function overLimitRowsRefused() {
  const many = [];
  for (let i = 0; i < D.LIMITS.projects + 1; i++) many.push(projectRow('p' + i));
  const v = D.validateSnapshot(snapshotBody(many), NOW);
  eq(v.ok, false, 'a project population over the reader bound is refused, not truncated');
  includes(v.reason, 'too many', 'the over-bound refusal names the bound');
})();

(function globalScopeRequiresCompleteComparablePopulations() {
  const two = D.validateSnapshot(snapshotBody([projectRow('a'), projectRow('b')]), NOW).snapshot;
  const ma = D.missionAcceptance(two.projects, { populationPartial: false, dropped: 0 });
  ok(ma.known, 'two complete matching populations aggregate');
  eq(ma.accepted, 4, 'accepted counts both populations (2+2)');
  eq(ma.declared, 8, 'declared counts both populations without double counting');
  const otherNs = D.validateSnapshot(snapshotBody([projectRow('a'), projectRow('b', { mission: missionEnvelope({ population_id: 'ns-b' }) })]), NOW).snapshot;
  eq(D.missionAcceptance(otherNs.projects, { populationPartial: false, dropped: 0 }).known, false,
    'different population namespaces never merge into one percentage');
  const incomplete = D.validateSnapshot(snapshotBody([projectRow('a'), projectRow('b', { mission: missionEnvelope({ declared_tasks: 5 }) })]), NOW).snapshot;
  eq(D.missionAcceptance(incomplete.projects, { populationPartial: false, dropped: 0 }).known, false,
    'a declared/observed mismatch refuses the global aggregate');
})();

/* ============================================ control 3: backend envelope authority -- */

(function refusedAndPartialEnvelopes() {
  const refused = D.validateMission(missionEnvelope({ availability: 'REFUSED', reason: 'the owning record refused projection' }), NOW);
  eq(refused.availability, 'REFUSED', 'a REFUSED envelope stays REFUSED');
  includes(String(refused.reason), 'refused', 'the envelope\'s own reason is surfaced');
  const snapR = D.validateSnapshot(snapshotBody([projectRow('p', { mission: missionEnvelope({ availability: 'REFUSED', reason: 'refused by source' }) })]), NOW).snapshot;
  eq(D.projectMission(snapR.projects[0]).known, false, 'a REFUSED mission yields no measured acceptance');

  const partial = D.validateMission(missionEnvelope({ availability: 'PARTIAL', reason: 'a population bound truncated the reading' }), NOW);
  eq(partial.availability, 'PARTIAL', 'a PARTIAL envelope stays PARTIAL');
  const snapP = D.validateSnapshot(snapshotBody([projectRow('p', { mission: missionEnvelope({ availability: 'PARTIAL', reason: 'bound truncated' }) })]), NOW).snapshot;
  eq(D.projectMission(snapP.projects[0]).known, false, 'a degraded PARTIAL population never yields a percentage');
  eq(D.missionAcceptance(snapP.projects, { populationPartial: false, dropped: 0 }).known, false, 'PARTIAL missions refuse the global aggregate');
})();

(function declaredSyntheticNeverEntersReal() {
  const demoMission = D.validateMission(missionEnvelope({ classification: 'DEMO' }), NOW);
  ok(demoMission.availability !== 'AVAILABLE' && demoMission.availability !== 'PARTIAL', 'a DEMO-classified mission is not an available REAL reading');
  includes(String(demoMission.reason), 'synthetic', 'the refusal names the synthetic classification');
  const demoCoord = D.validateCoordination(coordinationEnvelope({ classification: 'DEMO' }), NOW);
  ok(demoCoord.availability !== 'AVAILABLE', 'a DEMO-classified coordination is not an available REAL reading');
  const demoGit = D.validateGit(gitEnvelope({ classification: 'DEMO' }), NOW);
  ok(demoGit.availability !== 'AVAILABLE', 'a DEMO-classified git observation is not an available REAL reading');

  const snap = D.validateSnapshot(snapshotBody([projectRow('p', {
    mission: missionEnvelope({ classification: 'DEMO' }),
    coordination: coordinationEnvelope({ classification: 'DEMO' }),
    git: gitEnvelope({ classification: 'DEMO' }),
  })]), NOW).snapshot;
  const pm = D.projectMission(snap.projects[0]);
  eq(pm.known, false, 'declared synthetic mission data draws no REAL acceptance percentage');
  eq(D.missionAcceptance(snap.projects, { populationPartial: false, dropped: 0 }).known, false, 'synthetic missions refuse the global aggregate');
  const gitPage = P.gitPage({ snapshot: snap, mode: 'real', prefs: D.validatePrefs(null), state: { gitScope: 'all' }, project: snap.projects[0] });
  includes(gitPage, 'Git telemetry unavailable', 'declared synthetic git data renders unavailable in REAL, never a chart');
  excludes(gitPage, 'data-heatmap-day', 'no heatmap cells are drawn from declared synthetic data');
})();

(function invalidAndFutureMoments() {
  const bad = D.validateMission(missionEnvelope({ observed_at: 'not-a-timestamp' }), NOW);
  eq(bad.availability, 'UNAVAILABLE', 'an invalid observed_at refuses the mission reading');
  const future = D.validateMission(missionEnvelope({ observed_at: '2999-01-01T00:00:00+00:00' }), NOW);
  ok(future.availability !== 'AVAILABLE' || future.mission.freshness === 'UNKNOWN', 'a future observation is never a fresh current reading');
  if (future.availability === 'AVAILABLE') {
    const snap = D.validateSnapshot(snapshotBody([projectRow('p', { mission: missionEnvelope({ observed_at: '2999-01-01T00:00:00+00:00' }) })]), NOW).snapshot;
    eq(D.projectMission(snap.projects[0]).known, false, 'an undateable (future) mission moment draws no measured acceptance');
  }
  const badGit = D.validateGit(gitEnvelope({ observed_at: 'nope' }), NOW);
  eq(badGit.availability, 'UNAVAILABLE', 'an invalid git observed_at refuses the git reading');
})();

(function staleStaysHistoricalNotCurrent() {
  const snap = D.validateSnapshot(snapshotBody([projectRow('p', {
    freshness: 'FRESH', age_seconds: 5, /* a FRESH continuation row… */
    mission: missionEnvelope({ freshness: 'STALE', observed_at: '2026-09-01T00:00:00+00:00' }), /* …cannot make a stale mission current */
  })]), NOW).snapshot;
  const pm = D.projectMission(snap.projects[0]);
  ok(pm.known, 'a STALE but complete population stays measurable');
  eq(pm.historical, true, 'a STALE mission is flagged explicitly historical');
  const ma = D.missionAcceptance(snap.projects, { populationPartial: false, dropped: 0 });
  ok(ma.known && ma.historical, 'a global aggregate over a stale population is explicitly historical');
  includes(String(ma.note || ''), 'historical', 'the aggregate says it is not current worker activity');
})();

/* ============================================== control 4: active role distribution -- */

(function activeRolesComeFromObservedActiveAssignments() {
  const snap = D.validateSnapshot(snapshotBody([projectRow('p')]), NOW).snapshot;
  const rr = D.roleReadings(snap.projects[0]);
  ok(rr.rolesAvailable, 'a fresh explicit coordination contract makes roles available');
  const byRole = Object.fromEntries(rr.byRole.map((r) => [r.role, r]));
  eq(byRole.implementation_worker.active, 1, 'only the assignment declaring an active state counts as active');
  eq(byRole.implementation_worker.total, 2, 'the completed assignment stays declared but is not active');
  eq(byRole.operational_coordinator.active, 1, 'a running coordinator is active');
  eq(byRole.independent_reviewer.active, 0, 'a paused reviewer is not active');
  eq(byRole.transport_client.active, 0, 'a standby transport client is not active');
  eq(rr.activeTotal, 2, 'the active total counts observed active/running assignments only');
  ok(rr.activeTotal !== snap.projects[0].work.active, '`work` counts are never the role distribution');
  includes(P.coordination({ snapshot: snap, mode: 'real', prefs: D.validatePrefs(null), state: {}, project: snap.projects[0] }), 'active', 'the coordination view shows the active distribution');

  const stale = D.validateSnapshot(snapshotBody([projectRow('p', { coordination: coordinationEnvelope({ freshness: 'STALE', observed_at: '2026-08-01T00:00:00+00:00' }) })]), NOW).snapshot;
  const rrStale = D.roleReadings(stale.projects[0]);
  eq(rrStale.activeKnown, false, 'a STALE coordination source does not ground current activity');
  eq(rrStale.activeTotal, null, 'no active total is claimed from a stale source');
  eq(rrStale.historical, true, 'a stale coordination reading is labelled historical');

  const unknown = D.validateSnapshot(snapshotBody([projectRow('p', { coordination: coordinationEnvelope({ observed_at: '2999-01-01T00:00:00+00:00' }) })]), NOW).snapshot;
  const rrUnknown = D.roleReadings(unknown.projects[0]);
  eq(rrUnknown.activeKnown, false, 'an undateable coordination source leaves active unobserved');
  eq(rrUnknown.activeTotal, null, 'unknown never silently becomes zero active');

  const none = D.validateSnapshot(snapshotBody([projectRow('p', { coordination: null })]), NOW).snapshot;
  const rrNone = D.roleReadings(none.projects[0]);
  eq(rrNone.rolesAvailable, false, 'missing explicit roles stay unobserved');
  includes(rrNone.rolesReason, 'unobserved', 'the missing-role reason is explicit');
})();

/* ============================================== control 5: git from observations ----- */

(function rangesAndLabelsComeFromObservations() {
  const old = gitEnvelope({ observed_at: '2024-03-15T12:00:00+00:00' });
  const v = D.validateGit(old, NOW);
  eq(v.availability, 'AVAILABLE', 'an older but valid git observation is available');
  const snap = D.validateSnapshot(snapshotBody([projectRow('p', { git: old })]), NOW).snapshot;
  const page = P.gitPage({ snapshot: snap, mode: 'real', prefs: D.validatePrefs(null), state: { gitScope: 'all' }, project: snap.projects[0] });
  includes(page, '2024-03-15', 'the REAL range ends on the OBSERVED date');
  excludes(page, '2025-10-22', 'no hardcoded 2025 demo start');
  excludes(page, '2026-10-21', 'no hardcoded 2026 demo end');
  const labels = C.monthLabels('2023-03-16', '2024-03-15');
  eq(JSON.stringify(labels), JSON.stringify(['Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec', 'Jan', 'Feb', 'Mar']),
    'month labels derive from the observed range');
  const strip = C.gitStrip('local', v.git.local.daily, '2024-03-15');
  includes(strip, '2024-03-15', 'the last-35-day strip ends on the observed date');
  excludes(strip, '2026-', 'the strip never shows hardcoded 2026 demo days');
})();

(function backendShapedDailyArraysFlow() {
  const v = D.validateGit(gitEnvelope(), NOW);
  eq(v.availability, 'AVAILABLE', 'the backend envelope shape is accepted');
  eq(v.git.local.daily['2026-10-21'], 3, 'daily arrays become per-day counts');
  eq(v.git.ahead, null, 'ahead stays null without a comparable remote');
  eq(v.git.behind, null, 'behind stays null without a comparable remote');
  includes(v.git.remoteReason, 'not a zero count', 'a missing remote is unavailable, not zero');
  const withRemote = D.validateGit(gitEnvelope({
    comparable: true, ahead: 3, behind: 1,
    remote: { daily: [{ date: '2026-10-21', count: 4 }], total: 4, last_commit: 'x', branch: 'main', head: 'bbb2222' },
  }), NOW);
  eq(withRemote.git.ahead, 3, 'ahead reads only from a comparable ref pair');
  const notComparable = D.validateGit(gitEnvelope({ comparable: false, ahead: 9, remote: { daily: [], total: 0, last_commit: 'x', branch: 'main', head: 'h' } }), NOW);
  eq(notComparable.git.ahead, null, 'a non-comparable ref pair yields no ahead count — never total subtraction');
})();

(function unobservedSeriesIsNeverZero() {
  const noDaily = D.validateSnapshot(snapshotBody([projectRow('p', { git: gitEnvelope({ local: { daily: null, total: null, last_commit: 'x', branch: 'main', head: 'h' } }) })]), NOW).snapshot;
  const page = P.gitPage({ snapshot: noDaily, mode: 'real', prefs: D.validatePrefs(null), state: { gitScope: 'all' }, project: noDaily.projects[0] });
  includes(page, 'Local daily counts unavailable', 'a missing daily series renders unavailable');
  excludes(page, 'data-heatmap-day', 'no heatmap cells are fabricated for an unobserved series');
  const mini = ((c) => P.overview(c).toString())({ snapshot: noDaily, mode: 'real', prefs: D.validatePrefs(null), state: {}, project: noDaily.projects[0] });
  includes(mini, '—', 'the remote total is an em dash when unobserved');

  const noRemote = D.validateSnapshot(snapshotBody([projectRow('p')]), NOW).snapshot;
  const pageNoRemote = P.gitPage({ snapshot: noRemote, mode: 'real', prefs: D.validatePrefs(null), state: { gitScope: 'all' }, project: noRemote.projects[0] });
  includes(pageNoRemote, 'No comparable remote observation</b> — public and private histories are separate lineages and are never compared by commit count', 'a missing remote renders the one-line lineage boundary');
})();

(function subsetScopeIsDisclosed() {
  const snap = D.validateSnapshot(snapshotBody([projectRow('with-git'), projectRow('no-git', { git: null })]), NOW).snapshot;
  const page = P.gitPage({ snapshot: snap, mode: 'real', prefs: D.validatePrefs(null), state: { gitScope: 'all' }, project: snap.projects[0] });
  includes(page, '1 of the 2', 'an aggregate over a subset of attached repos discloses the subset');
  includes(page, 'never presented as the full selected scope', 'the disclosure states it is not the full scope');
  const overview = P.overview({ snapshot: snap, mode: 'real', prefs: D.validatePrefs(null), state: {}, project: snap.projects[0] });
  includes(overview, '1 of 2', 'the overview git summary discloses its subset too');
})();

(function localWithRemoteIndependentlyUnavailable() {
  const snap = D.validateSnapshot(snapshotBody([projectRow('p', { git: gitEnvelope({ availability: 'PARTIAL', reason: 'the remote comparison could not be computed' }) })]), NOW).snapshot;
  const page = P.gitPage({ snapshot: snap, mode: 'real', prefs: D.validatePrefs(null), state: { gitScope: 'all' }, project: snap.projects[0] });
  includes(page, 'data-heatmap-day', 'PARTIAL local observations still draw the LOCAL heatmap');
  includes(page, 'No comparable remote observation</b> — public and private histories are separate lineages and are never compared by commit count', 'the independently unavailable remote renders the one-line lineage boundary');
})();

/* ==================================== native quota honesty -------------------------- */
(function quotaFreshnessAndVocabulary() {
  const resource = (freshness, observed, extra = {}) => ({
    pool_id: 'pool-a', kind: 'native', window: 'rolling_5h', window_name: 'rolling_5h',
    native_remaining: 42, native_limit: 100, native_unit: 'tokens', availability: 'AVAILABLE',
    freshness, observed_at: observed, resets_at: '2026-10-22T15:00:00+00:00', ...extra,
  });
  const render = (resources) => {
    const snap = D.validateSnapshot(snapshotBody([projectRow('quota', { resources })]), NOW).snapshot;
    return P.capacity({ snapshot: snap, mode: 'real', prefs: D.validatePrefs({ tz: 'UTC' }), state: {}, project: snap.projects[0] });
  };
  const stale = render([resource('STALE', '2026-09-01T09:30:00+00:00')]);
  ok(stale.includes('Historical reading · not current capacity'), 'stale quota is explicitly historical');
  ok(stale.includes('datetime="2026-09-01T09:30:00+00:00"'), 'historical observed time keeps its exact ISO');
  ok(stale.includes('datetime="2026-10-22T15:00:00+00:00"'), 'reported reset keeps its exact ISO');
  const staleWindow = (stale.match(/<div class="window historical-window"[\s\S]*?<\/div>/) || [''])[0];
  excludes(staleWindow, 'class="track', 'stale window never draws a current filled bar');
  includes(stale, 'Source freshness', 'quota facts include source freshness separately');
  includes(stale, 'Dispatch authorization</b> · not observed in this snapshot', 'no dispatch authorization is inferred');
  ok(!/\b(?:AVAILABLE|qualified|disabled)\b/.test((stale.match(/<div class="window historical-window"[\s\S]*?<\/div>/) || [''])[0]), 'a quota pool does not imply availability, qualification or disabled status');
  const fresh = render([resource('FRESH', '2026-10-22T09:30:00+00:00')]);
  ok(/class="window"[\s\S]*?class="track"/.test(fresh), 'fresh quota keeps the current filled bar');
  ok(fresh.includes('Observed quota</b> · current:'), 'fresh quota is identified as current');
  const authorized = render([resource('FRESH', '2026-10-22T09:30:00+00:00', { route_authorization: 'route policy says inspect only' })]);
  ok(authorized.includes('Dispatch authorization</b> · route policy says inspect only'), 'an explicit authorization field is shown verbatim');
  const vocabulary = render([]);
  for (const [id, name] of Object.entries({ codex: 'Codex', claude: 'Claude', glm: 'GLM', vendor_d: 'Vendor D', vendor_g: 'Vendor G', vendor_x: 'Vendor X', kimi: 'Kimi', qwen: 'Qwen' })) {
    includes(vocabulary, '<b>' + name + '</b><small>' + id + '</small>', name + ' has a readable name and original id');
  }
})();

(function gitRemoteNeverShowsCountsAndDisclosesProvenance() {
  const snap = D.validateSnapshot(snapshotBody([projectRow('git', { git: gitEnvelope({ comparable: true, ahead: 1, behind: 0, remote: { daily: [], total: 73, last_commit: 'remote', branch: 'main', head: 'r1' } }) })]), NOW).snapshot;
  const page = P.gitPage({ snapshot: snap, mode: 'real', prefs: D.validatePrefs(null), state: { gitScope: 'all' }, project: snap.projects[0] }, true);
  ok(page.includes('data-heatmap-day'), 'the project Git view keeps the observed local heatmap');
  ok(page.includes('<details class="git-provenance"><summary>Provenance</summary>'), 'Git provenance is disclosed in details');
  excludes(page, D.fmtInt(snap.projects[0].git.git.remote.total), 'the remote commit count is never rendered');
})();

(function navigationParentActiveStates() {
  const pages = ['overview', 'projects', 'project', 'execution', 'quality', 'activity', 'capacity', 'decisions', 'git', 'projectgit', 'coordination', 'settings'];
  for (const page of pages) {
    MCApp.state.page = page;
    const html = MCApp.navHTML();
    eq((html.match(/ class="nav-item[^\"]* active/g) || []).length, 1, page + ' has exactly one active navigation item');
    eq((html.match(/aria-current="page"/g) || []).length, 1, page + ' has exactly one aria-current item');
    const parent = { project: 'projects', projectgit: 'git', coordination: 'execution' }[page] || page;
    ok(new RegExp('data-page="' + parent + '"[^>]*aria-current="page"').test(html), page + ' maps to its expected navigation item');
  }
})();

/* ==================================== navigation + rendering contracts (both modes) -- */

(function navigationAndPages() {
  for (const [id] of P.NAV) ok(!!P.PAGE_NAMES[id], 'every navigation entry names a real page: ' + id);
  for (const extra of ['projectgit']) ok(!!P.PAGE_NAMES[extra], 'drill-down page exists: ' + extra);

  const real = D.validateSnapshot(snapshotBody([projectRow('xss')]), NOW).snapshot;
  const ctxReal = { snapshot: real, mode: 'real', prefs: D.validatePrefs(null), state: { query: '', gitScope: 'all', cap: 'C1' }, project: real.projects[0] };
  const demoSnap = D.validateSnapshot(F.snapshot(), NOW).snapshot;
  const ctxDemo = { snapshot: demoSnap, mode: 'demo', prefs: D.validatePrefs(null), state: { query: '', gitScope: 'all' }, project: demoSnap.projects[0] };
  const renderers = ['overview', 'projects', 'project', 'execution', 'quality', 'activity', 'capacity', 'decisions', 'gitPage', 'coordination', 'settings'];
  for (const name of renderers) {
    for (const [label, ctx] of [['REAL', ctxReal], ['DEMO', ctxDemo]]) {
      let html = '';
      try { html = String(P[name](ctx, name === 'gitPage' ? true : undefined)); } catch (e) {
        ok(false, name + ' renders in ' + label + ' mode (threw: ' + (e && e.message) + ')');
        continue;
      }
      ok(html.length > 40, name + ' renders content in ' + label + ' mode');
      excludes(html, '<script>alert(1)</script>', name + ' escapes untrusted text in ' + label + ' mode');
    }
  }
  const nav = ['project', 'execution', 'projectgit', 'coordination'];
  for (const n of nav) includes(String(P.projectCard(ctxReal, real.projects[0])), 'data-page', 'project cards navigate');
})();

/* Parse the module output as elements, so an escaped tag in heading text cannot be
   mistaken for a sibling badge. Only standard tags and the entities used here matter. */
function parsePage(html) {
  const root = { tag: '#root', attrs: '', children: [] }, stack = [root];
  const voids = new Set(['area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr']);
  const decode = text => text.replace(/&(#x[0-9a-f]+|#[0-9]+|amp|lt|gt|quot|apos);/gi, (_, entity) => {
    if (entity[0] === '#') return String.fromCodePoint(entity[1].toLowerCase() === 'x' ? parseInt(entity.slice(2), 16) : Number(entity.slice(1)));
    return { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'" }[entity.toLowerCase()];
  });
  for (let i = 0; i < html.length;) {
    if (html[i] !== '<') {
      let end = html.indexOf('<', i); if (end < 0) end = html.length;
      stack.at(-1).children.push({ tag: '#text', text: decode(html.slice(i, end)) }); i = end; continue;
    }
    if (html.startsWith('<!--', i)) { const end = html.indexOf('-->', i + 4); i = end < 0 ? html.length : end + 3; continue; }
    let end = i + 1, quote = '';
    for (; end < html.length; end++) {
      const c = html[end];
      if (quote) { if (c === quote) quote = ''; }
      else if (c === '"' || c === "'") quote = c;
      else if (c === '>') break;
    }
    const token = html.slice(i + 1, end); i = end + 1;
    const match = token.match(/^\s*(\/?)\s*([a-z][\w:-]*)/i); if (!match) continue;
    const tag = match[2].toLowerCase();
    if (match[1]) { while (stack.length > 1 && stack.at(-1).tag !== tag) stack.pop(); if (stack.at(-1).tag === tag) stack.pop(); continue; }
    const node = { tag, attrs: token.slice(match[0].length), children: [], parent: stack.at(-1) };
    stack.at(-1).children.push(node);
    if (!voids.has(tag) && !/\/\s*$/.test(token)) stack.push(node);
  }
  return root;
}
function elements(node, predicate) {
  const out = [];
  for (const child of node.children || []) {
    if (child.tag !== '#text') { if (predicate(child)) out.push(child); out.push(...elements(child, predicate)); }
  }
  return out;
}
function hasClass(node, name) {
  const match = node.attrs.match(/\bclass\s*=\s*["']([^"']*)["']/);
  return !!match && match[1].split(/\s+/).includes(name);
}
function nodeText(node) { return node.tag === '#text' ? node.text : (node.children || []).map(nodeText).join(''); }

control(function renderedBadgesAndPreview() {
  const real = D.validateSnapshot(snapshotBody([projectRow('test')]), NOW).snapshot;
  const demo = D.validateSnapshot(F.snapshot(), NOW).snapshot;
  const renderers = Object.keys(P.PAGE_NAMES);
  for (const [mode, snapshot] of [['real', real], ['demo', demo]]) {
    const ctx = { mode, snapshot, prefs: D.validatePrefs(null), state: { query: '', gitScope: 'all', cap: 'C1' }, project: snapshot.projects[0] };
    for (const page of renderers) {
      const html = page === 'git' || page === 'projectgit' ? P.gitPage(ctx, page === 'projectgit') : P[page](ctx);
      excludes(html, '&lt;span', page + ' in ' + mode + ' has no escaped badge markup');
      const tree = parsePage(html);
      if (page === 'projects' && mode === 'demo') {
        const heading = elements(tree, n => n.tag === 'h2' && nodeText(n).includes('Capability delivery map'));
        eq(heading.length, 1, 'delivery map has one heading');
        if (heading.length) {
          eq(nodeText(heading[0]), 'Capability delivery map', 'delivery map heading contains plain text');
          const siblings = heading[0].parent.children.filter(n => n.tag !== '#text' && hasClass(n, 'mode-tag'));
          eq(siblings.length, 1, 'delivery map tag is a sibling of its heading');
          if (siblings.length) eq(nodeText(siblings[0]), 'DEMO / SYNTHETIC DATA', 'delivery map tag identifies synthetic data');
        }
      }
      if (page === 'settings') {
        const previewBadges = elements(tree, n => hasClass(n, 'mode-tag') && nodeText(n) === 'UI EXAMPLE / STATIC PRESENTATION DATA');
        eq(previewBadges.length, 1, 'settings preview keeps its full static presentation badge in ' + mode);
        const preview = elements(tree, n => hasClass(n, 'preview-histogram'));
        eq(preview.length, 1, 'settings has one chart sample in ' + mode);
        if (!preview.length) continue;
        const ticks = elements(preview[0], n => hasClass(n, 'chart-ticks'));
        eq(ticks.length, 1, 'settings chart sample keeps its tick row in ' + mode);
        if (ticks.length) {
          excludes(nodeText(ticks[0]).replace(/\s+/g, ''), 'adf', 'settings ticks have no placeholder letter strip in ' + mode);
          eq(elements(ticks[0], n => n.tag === 'span').map(nodeText).join('|'), 'sample 1|sample 4|sample 6', 'settings ticks describe sample sequence in ' + mode);
        }
        const chart = elements(preview[0], n => n.tag === 'div' && hasClass(n, 'histogram'));
        eq(chart.length, 1, 'settings sample retains its accessible chart in ' + mode);
        if (chart.length) {
          ok(/\brole="img"/.test(chart[0].attrs) && /\baria-label="Series:/.test(chart[0].attrs), 'settings sample keeps the chart name in ' + mode);
          eq(elements(chart[0], n => n.tag === 'span').map(nodeText).join(','), '2,5,3,7,4,6', 'settings sample retains six quantities in ' + mode);
        }
      }
    }
  }
});

control(function responsiveSourceRules() {
  const css = fs.readFileSync(process.env.MC_ORACLE_CSS || path.join(MC, 'tokens.css'), 'utf8');
  const bare = css.replace(/\/\*[\s\S]*?\*\//g, '');
  const grid = bare.match(/@media\(min-width:761px\) and \(max-width:1100px\)\{\s*([^{}]+)\{grid-template-columns:repeat\(auto-fit,minmax\(min\(100%,(\d+)px\),1fr\)\)\}/);
  ok(!!grid && Number(grid[2]) >= 240 && ['.g3', '.g4', '.overview-lower', '.wide-left', '.execution-grid', '.capacity-layout'].every(s => grid[1].split(',').includes(s)), 'tablet grids choose content-based tracks of at least 240px');
  const rules = [...bare.matchAll(/([^{}]+)\{([^{}]*)\}/g)];
  for (const badge of ['.freshness-chip', '.mode-tag', '.chip', '.evidence-type']) {
    const matching = rules.filter(x => x[1].split(',').map(s => s.trim()).includes(badge));
    const whitespace = matching.filter(x => /white-space:/.test(x[2])).at(-1);
    const wrapping = matching.filter(x => /overflow-wrap:/.test(x[2])).at(-1);
    ok(!!whitespace && !!wrapping && /white-space:\s*nowrap/.test(whitespace[2]) && /overflow-wrap:\s*normal/.test(wrapping[2]), badge + ' stays on one line as a whole item');
  }
  const declarationsFor = selector => rules.filter(x => x[1].split(',').map(s => s.trim()).includes(selector)).map(x => x[2]);
  for (const chart of ['.segmented', '.histogram', '.chart-ticks']) {
    const declarations = declarationsFor('.preview-chart-block>' + chart);
    ok(declarations.some(d => /(?:^|;)\s*width:\s*100%\s*(?:;|$)/.test(d)) &&
      declarations.some(d => /(?:^|;)\s*min-width:\s*0\s*(?:;|$)/.test(d)),
      'preview ' + chart + ' fills its narrow grid cell without a fixed minimum');
  }
  const ticks = declarationsFor('.preview-chart-block>.chart-ticks');
  ok(ticks.some(d => /(?:^|;)\s*justify-content:\s*space-between\s*(?:;|$)/.test(d) &&
    /(?:^|;)\s*gap:\s*[4-9]px\s*(?:;|$)/.test(d)),
    'preview tick labels distribute across the chart width with space between labels');
  const oneColumn = bare.indexOf('.preview-canvas{container-type:inline-size}.preview-charts{grid-template-columns:minmax(0,1fr)}.preview-histogram{grid-column:auto}');
  const twoColumns = bare.indexOf('@container(min-width:259px){.preview-charts{grid-template-columns:repeat(2,minmax(0,1fr))}.preview-histogram{grid-column:1/-1}}');
  const threeColumns = bare.indexOf('@container(min-width:518px){.preview-charts{grid-template-columns:minmax(0,.8fr) minmax(0,1fr) minmax(0,1.4fr)}.preview-histogram{grid-column:auto}}');
  ok(oneColumn >= 0, 'preview canvas measures available width and gives each chart one full cell below 259px');
  ok(twoColumns > oneColumn, 'two preview columns start only when each can be at least 120px with a 19px gap');
  ok(threeColumns > twoColumns, 'the original three-column preview returns only when its narrowest chart can be at least 120px');
});

(function projectEvidenceUsesStructuredCards() {
  const render = (rows, resources = []) => {
    const snap = D.validateSnapshot(snapshotBody([projectRow('evidence', { verification: rows, resources })]), NOW).snapshot;
    return String(P.project({ snapshot: snap, mode: 'real', prefs: D.validatePrefs({ tz: 'UTC' }), state: {}, project: snap.projects[0] }));
  };
  const outsideTechnicalDetails = (html) => html.replace(/<pre>[\s\S]*?<\/pre>/g, '');
  const real = render([{ name: 'acceptance_repairs', kind: 'record', schema: 'rp-coordination-1', value: '{"mode":"coordination"}', summary: { mode: 'observed', observed_at: '2026-10-25T12:00:00Z', assignments: 2 }, detail: '{"mode":"coordination"}' }]);
  includes(real, 'View technical details', 'Project evidence uses the shared technical details disclosure');
  includes(real, 'acceptance_repairs · ', 'Project evidence includes provenance key and project');
  excludes(real.replace(/<pre>[\s\S]*?<\/pre>/g, ''), '{&quot;', 'structured evidence JSON is outside ordinary presentation only in pre');
  const legacyValue = '{"source":"legacy","nested":{"declared":true}}';
  const legacy = render([{ name: 'legacy', value: legacyValue }]);
  includes(legacy, 'structured record · no summary declared by the source', 'legacy JSON receives neutral summary fallback');
  includes(legacy, '<pre>' + legacyValue.replace(/"/g, '&quot;') + '</pre>', 'legacy JSON is retained, escaped, in technical details');
  excludes(legacy.replace(/<pre>[\s\S]*?<\/pre>/g, ''), legacyValue.replace(/"/g, '&quot;'), 'legacy JSON never appears in ordinary presentation');
  const missionRecord = { scope: 'mission scope', population_id: 'population-a', mode: 'REAL', complete: true, declared_tasks: 8, capabilities: 3, payload: 'm'.repeat(280) };
  const coordinationRecord = { mode: 'coordination mode', assignments: 12, payload: 'c'.repeat(280) };
  const plainRecord = Object.fromEntries(Array.from({ length: 30 }, (_, i) => ['key' + i, 'value' + i]));
  const longList = Array.from({ length: 60 }, (_, i) => 'item-' + i);
  const serverRow = (name, record, kind, schema, summary) => {
    const compactPython = JSON.stringify(record).replace(/,/g, ', ').replace(/:/g, ': ');
    return { name, kind, schema, summary, detail: JSON.stringify(record, null, 2), value: compactPython.slice(0, 200) };
  };
  const shapedRows = [
    serverRow('mission-shaped', missionRecord, 'record', 'rp-mission-1', { scope: missionRecord.scope, population_id: missionRecord.population_id, mode: missionRecord.mode, complete: true, declared_tasks: 8, capabilities: 3 }),
    serverRow('coord-shaped', coordinationRecord, 'record', 'rp-coordination-1', { mode: coordinationRecord.mode, assignments: 12 }),
    serverRow('plain-shaped', plainRecord, 'record', null, { fields: ['key0', 'key1', 'key2'] }),
    serverRow('list-shaped', longList, 'list', null, { items: 60 }),
  ];
  for (const row of shapedRows) eq(row.value.length, 200, row.name + ' matches the server 200-character excerpt shape');
  const shaped = render(shapedRows);
  excludes(shaped, 'declared structured value is not valid JSON', 'valid technical details win over clipped legacy values');
  excludes(shaped, 'Value abbreviated by the 200-character display limit', 'complete technical detail is not classified from the clipped display field');
  includes(shaped, '<dd>mission scope</dd>', 'mission declared scope remains visible');
  includes(shaped, '<dd>population-a</dd>', 'mission declared population remains visible');
  includes(shaped, '<dd>Declared complete</dd>', 'mission declared completion remains visible');
  includes(shaped, '<dd>8</dd>', 'mission declared task count remains visible');
  includes(shaped, '<dd>3</dd>', 'mission declared capability count remains visible');
  includes(shaped, '<dd>12</dd>', 'coordination declared assignments remain visible');
  includes(shaped, 'structured record · 3 fields', 'plain record declared summary remains visible');
  includes(shaped, '<dd>60</dd>', 'list declared item count remains visible');
  excludes(outsideTechnicalDetails(shaped), '{"', 'unescaped JSON is absent outside technical details');
  excludes(outsideTechnicalDetails(shaped), '{&quot;', 'escaped JSON is absent outside technical details');
  includes(shaped, '<pre>{\n  &quot;scope&quot;:', 'pretty technical JSON remains in preformatted details');
  const legacyExcerptValue = JSON.stringify({ source: 'legacy', payload: 'z'.repeat(240) }).replace(/,/g, ', ').replace(/:/g, ': ').slice(0, 200);
  const legacyExcerpt = render([{ name: 'legacy clipped JSON', value: legacyExcerptValue }]);
  eq(legacyExcerptValue.length, 200, 'legacy excerpt is exactly the source field limit');
  excludes(legacyExcerpt, 'declared structured value is not valid JSON', 'legacy clipped JSON is not mislabeled malformed');
  includes(legacyExcerpt, 'Value reaches the source\'s 200-character limit and may be abbreviated', 'exact-limit excerpt is classified by source length');
  excludes(outsideTechnicalDetails(legacyExcerpt), legacyExcerptValue.replace(/"/g, '&quot;'), 'legacy JSON excerpt stays in technical details');
  const truncatedBroken = render([{ name: 'truncated detail', kind: 'record', value: '{also broken', detail: '{still broken', detail_truncated: true, summary: { fields: ['declared'] } }]);
  excludes(truncatedBroken, 'declared structured value is not valid JSON', 'truncated unparsable technical detail is abbreviated rather than malformed');
  includes(truncatedBroken, 'Technical detail truncated by the source', 'source detail truncation is described accurately');
  includes(truncatedBroken, 'structured record · 1 fields', 'truncated detail does not remove declared summary');
  const abbreviatedRecord = render([{ name: 'abbreviated record', kind: 'list', value: 'x'.repeat(240) }]);
  excludes(outsideTechnicalDetails(abbreviatedRecord), 'x'.repeat(30), 'abbreviated non-text excerpt stays out of inline presentation');
  includes(abbreviatedRecord, 'Value abbreviated by the 200-character display limit · full source value is not available here', 'sanitizer-clipped value note describes unavailable source');
  const detailOnly = render([{ name: 'detail only value', kind: 'record', value: 'not rendered inline', detail: 'value shown only in details' }]);
  includes(detailOnly, '<pre>value shown only in details</pre>', 'value shown only in technical details remains available');
  excludes(outsideTechnicalDetails(detailOnly), 'value shown only in details', 'details-only value does not leak inline');
  const demoText = render([{ name: 'synthetic suite', kind: 'text', value: '4 passed / 0 failed cases (synthetic)', summary: { status: '4 passed / 0 failed cases (synthetic)' } }]);
  includes(demoText, '4 passed / 0 failed cases (synthetic)', 'plain text evidence remains readable');
  const realScalarSnap = D.validateSnapshot(snapshotBody([projectRow('real-scalar', { verification: [{ name: 'scalar check', value: '4 passed / 0 failed cases (synthetic)' }] })]), NOW).snapshot;
  const realScalarHtml = String(P.project({ snapshot: realScalarSnap, mode: 'real', prefs: D.validatePrefs({ tz: 'UTC' }), state: {}, project: realScalarSnap.projects[0] }));
  const realScalarOrdinary = realScalarHtml.replace(/<pre>[\s\S]*?<\/pre>/g, '');
  includes(realScalarOrdinary, '<p class="evidence-status">4 passed / 0 failed cases (synthetic)</p>', 'REAL sanitizer path keeps a no-kind plain value visible outside technical details');
  excludes(realScalarOrdinary, '<p class="evidence-fallback">not declared</p>', 'REAL no-kind plain value does not use the not declared summary fallback');
  const malformed = render([{ name: 'broken', kind: 'record', value: '{broken JSON' }]);
  includes(malformed, 'unavailable · declared structured value is not valid JSON', 'malformed declared record is explicitly unavailable');
  includes(malformed, '<pre>{broken JSON</pre>', 'malformed declared record remains available in technical details');
  includes(malformed, 'Observed time not declared · freshness not declared', 'unknown timing remains explicit');
  includes(malformed, 'unavailable · declared structured value is not valid JSON', 'malformed declared record remains explicitly classified');
  const malformedWithSummary = render([{ name: 'broken summary', kind: 'record', value: '{broken JSON', schema: 'rp-mission-1', summary: { scope: 'kept scope', complete: true } }]);
  includes(malformedWithSummary, '<dd>kept scope</dd>', 'malformed note appends without replacing declared fields');
  includes(malformedWithSummary, 'unavailable · declared structured value is not valid JSON', 'malformed note is appended to declared fields');
  const scalar = render([{ name: 'count', value: '42' }]);
  includes(scalar, '<p class="evidence-status">42</p>', 'JSON scalar remains ordinary inline text');
  for (const [kind, scalarJson] of [['record', '42'], ['list', 'true'], ['record', 'null']]) {
    const scalarEvidence = render([{ name: 'valid JSON scalar', kind, value: scalarJson }]);
    excludes(scalarEvidence, 'declared structured value is not valid JSON', kind + ' JSON scalar is valid JSON');
    includes(outsideTechnicalDetails(scalarEvidence), scalarJson, kind + ' JSON scalar is shown as ordinary text');
  }
  const truncatedSource = '{"payload":"' + 'x'.repeat(240) + '"}';
  const abbreviated = render([{ name: 'long record', kind: 'record', value: truncatedSource }]);
  includes(abbreviated, 'Value abbreviated by the 200-character display limit · full source value is not available here', 'valid oversized JSON is classified as abbreviated');
  includes(abbreviated, '<pre>{&quot;payload&quot;:&quot;' + 'x'.repeat(187) + '…</pre>', 'abbreviated excerpt is available in technical details');
  excludes(abbreviated, 'declared structured value is not valid JSON', 'abbreviated JSON is never called malformed');
  const abbreviatedText = render([{ name: 'long text', kind: 'text', value: 'x'.repeat(240) }]);
  includes(abbreviatedText, '<p class="evidence-status">' + 'x'.repeat(199) + '…</p>', 'abbreviated value is inline only for declared text');
  const draft = render([{ name: 'draft', value: '[draft] note' }]);
  includes(draft, '<p class="evidence-status">[draft] note</p>', 'bracket prose is ordinary text');
  const braceProse = render([{ name: 'note', value: '{ not a record' }]);
  includes(braceProse, '<p class="evidence-status">{ not a record</p>', 'brace prose without structured kind is ordinary text');
  includes(braceProse, 'type not declared', 'undeclared kind uses the undeclared type label');
  const detailFallback = render([{ name: 'fallback detail', kind: 'record', value: 'source text' }]);
  includes(detailFallback, '<pre>source text</pre>', 'technical details fall back to the value when detail is empty');
  const fallbackText = render([{ name: 'inline fallback detail', value: 'source text' }]);
  includes(fallbackText, 'No separate technical detail declared · the full source value is shown above', 'technical details avoid repeating a complete inline value');
  eq((fallbackText.match(/source text/g) || []).length, 1, 'complete fallback value occurs only once');
  const emptyStatus = render([{ name: 'empty status', kind: 'text', value: '', summary: { status: '   ' } }]);
  excludes(emptyStatus, '<p class="evidence-status"></p>', 'empty text status does not render an empty paragraph');
  ok(!/<p class="evidence-status">\s*<\/p>/.test(emptyStatus), 'whitespace status does not emit an empty evidence-status paragraph');
  const whitespace = render([{ name: 'whitespace', value: '   ' }]);
  includes(whitespace, '<pre>Technical details unavailable · not declared</pre>', 'whitespace-only value is unavailable');
  excludes(whitespace, '<pre> </pre>', 'whitespace-only value does not become a blank technical pre');
  const emptyRecord = render([{ name: 'empty record', kind: 'record', value: '{}', summary: { fields: [] } }]);
  includes(emptyRecord, 'structured record · 0 fields', 'empty declared record restores the zero-fields condition');
  const structuredStatus = render([{ name: 'structured status', kind: 'text', value: '', summary: { status: '{"ok":true}' } }]);
  includes(structuredStatus, 'Structured status is available in technical details.', 'structured status gets a neutral inline note');
  includes(structuredStatus, 'Declared status: {&quot;ok&quot;:true}', 'structured status is disclosed under a declared status line');
  excludes(structuredStatus.replace(/<pre>[\s\S]*?<\/pre>/g, ''), '{&quot;ok&quot;', 'structured status is not shown inline');
  const many = render(Array.from({ length: 8 }, (_, i) => ({ name: 'check' + i, kind: 'text', value: 'ok', summary: { status: 'ok' } })));
  const windowResource = (authorization) => [{ pool_id: 'pool-a', window: 'hour', route_authorization: authorization, freshness: 'FRESH', native_remaining: 2, native_limit: 5, observed_at: '2026-10-25T12:00:00Z' }];
  const windowHtml = render([], windowResource({ allowed: true, source: 'declared' }));
  includes(windowHtml, 'structured authorization record', 'non-string route authorization is summarized without inline JSON');
  includes(windowHtml, '<summary>View authorization details</summary><pre>{', 'non-string authorization source remains available in technical details');
  includes(windowHtml, '&quot;allowed&quot;: true', 'authorization disclosure preserves its declared scalar value');
  excludes(windowHtml.replace(/<pre>[\s\S]*?<\/pre>/g, ''), '{&quot;allowed&quot;', 'authorization JSON is absent from ordinary markup');
  const authArray = render([], windowResource(['route-a', 'route-b']));
  includes(authArray, 'structured authorization record', 'array authorization is summarized as structured');
  const authBoolean = render([], windowResource(false));
  includes(authBoolean, 'Dispatch authorization</b> · false', 'boolean authorization is rendered literally');
  excludes(authBoolean, 'structured authorization record', 'boolean authorization is not labeled structured');
  const authNumber = render([], windowResource(7));
  includes(authNumber, 'Dispatch authorization</b> · 7', 'number authorization is rendered literally');
  const authEmpty = render([], windowResource(''));
  includes(authEmpty, 'Dispatch authorization</b> · declared empty', 'empty authorization string is explicitly declared empty');
  const authNull = render([], windowResource(null));
  includes(authNull, 'Dispatch authorization</b> · not observed in this snapshot', 'null authorization remains not observed');
  includes(many, '2 more on ', 'Project evidence announces rows beyond its six-card slice');
  ok((many.match(/class="evidence-card"/g) || []).length === 6, 'Project evidence renders at most six cards');
})();

(function ringLabelPlannerAndAccessibleDescriptions() {
  const labels = ['18/36', '8/12', '100%', '120/240', '1000/2000', '7', '—'];
  const sizes = [43, 44, 45, 52, 55, 56, 58, 60, 62, 64, 65, 66, 70, 72, 85, 88];
  const preferred = [11, 13, 14, 17, 18, 20, 22, 23, 26];
  const factors = [0.92, 1, 1.12];
  const measureFor = (text, offset) => (f) => ({
    width: 0.55 * [...text].length * f, height: 0.72 * f,
    dx: offset ? 0.05 * f : 0, dy: offset ? 0.04 * f : 0,
  });
  for (const label of labels) for (const sizePx of sizes) for (const preferredPx of preferred) for (const offset of [false, true]) {
    const measure = measureFor(label, offset);
    const plan = C.ringLabelPlan({ sizePx, preferredPx, scale: 1, measure });
    const fitsAt = (f, clearance) => { const m = measure(f); return Math.hypot(Math.abs(m.dx) + m.width / 2, Math.abs(m.dy) + m.height / 2) <= 0.41 * sizePx - clearance; };
    const preferred = Math.max(11, preferredPx);
    ok(plan && plan.fontPx >= 11, 'ring label plans never fall below the 11px floor');
    if (fitsAt(preferred, 0.1)) {
      eq(plan.placement, 'inside', 'a fitting preferred label stays inside');
      eq(plan.fontPx, preferred, 'a fitting preferred label keeps its exact size');
    } else {
      ok(plan.placement === 'inside' || plan.placement === 'outside', 'overprinting preferred labels have a valid plan');
      if (plan.placement === 'inside') {
        ok(fitsAt(plan.fontPx, 1.5), 'shrunk ring label satisfies the strict ink-box fit inequality');
        if (plan.fontPx + 0.25 !== preferred) ok(!fitsAt(plan.fontPx + 0.25, 1.5), 'next quarter-pixel size fails strict fit');
      } else ok(!fitsAt(11, 1.5), 'outside placement is used only when no 11px label fits');
    }
    if (plan.placement === 'outside') for (const scale of factors) {
      const outside = C.ringLabelPlan({ sizePx, preferredPx, scale, measure });
      eq(outside.fontPx, Math.max(11, Math.min(Math.max(11, preferredPx), 12 * scale)), 'outside label size follows scale and floor');
    }
  }
  let signedOffsetCase = null;
  signedOffsets: for (const sizePx of sizes) for (const preferredPx of preferred) for (const label of labels) {
    const base = measureFor(label, false), positive = (f) => ({ ...base(f), dx: 0.05 * f, dy: 0.04 * f });
    const negative = (f) => ({ ...base(f), dx: -0.05 * f, dy: -0.04 * f });
    const zeroPlan = C.ringLabelPlan({ sizePx, preferredPx, scale: 1, measure: base });
    const positivePlan = C.ringLabelPlan({ sizePx, preferredPx, scale: 1, measure: positive });
    const negativePlan = C.ringLabelPlan({ sizePx, preferredPx, scale: 1, measure: negative });
    if (JSON.stringify(positivePlan) !== JSON.stringify(zeroPlan)) {
      eq(JSON.stringify(negativePlan), JSON.stringify(positivePlan), 'negative label offsets plan identically to positive offsets');
      signedOffsetCase = { sizePx, preferredPx, label };
      break signedOffsets;
    }
  }
  ok(signedOffsetCase, 'offset oracle includes a plan changed by nonzero offsets');
  for (const sizePx of [0, -1, NaN]) eq(C.ringLabelPlan({ sizePx, preferredPx: 14, scale: 1, measure: measureFor('x', false) }), null, 'invalid ring sizes return null');
  for (const preferredPx of [0, -1, NaN]) eq(C.ringLabelPlan({ sizePx: 44, preferredPx, scale: 1, measure: measureFor('x', false) }), null, 'invalid preferred sizes return null');
  const floorPlan = C.ringLabelPlan({ sizePx: 88, preferredPx: 8, scale: 1, measure: measureFor('x', false) });
  eq(floorPlan.fontPx, 11, 'preferred sizes below 11 are treated as 11');
  let returned = false;
  try { C.fitRingLabels({}); returned = true; } catch (e) { returned = false; }
  ok(returned, 'fitRingLabels safely returns when document is undefined');
  const fraction = C.ring(1, 4);
  includes(fraction, 'role="img"', 'fraction ring keeps image semantics');
  includes(fraction, 'aria-label="1 of 4; 25 percent"', 'fraction ring has exact measured accessible description');
  includes(C.ring(1, 2), 'aria-label="1 of 2; 50 percent"', 'percentage ring has exact measured accessible description');
  includes(C.ring(0, 2), 'aria-label="0 of 2; 0 percent"', 'known zero stays measured');
  includes(C.ring(null, null), 'aria-label="Unmeasured, not zero"', 'dash ring stays explicitly unmeasured');
  for (const args of [[null, null, null, '—'], [5, null, null, '—']]) {
    const markup = C.ring(...args);
    includes(markup, 'aria-label="Unmeasured, not zero"', 'explicit dash aria remains unmeasured');
    includes(markup, '<strong>—</strong>', 'explicit dash remains visible');
  }
  includes(C.ring(null, null, '', '3'), 'aria-label="3; Unmeasured, not zero"', 'custom count preserves unmeasured semantics');
  includes(C.ring(null, null, '', 'Off'), 'aria-label="Off; Unmeasured, not zero"', 'custom status preserves unmeasured semantics');
  const escapedLabel = C.ring(null, null, '', '<b>&"');
  includes(escapedLabel, 'aria-label="&lt;b&gt;&amp;&quot;; Unmeasured, not zero"', 'custom aria label is escaped');
  excludes(escapedLabel, '<b>', 'custom label markup is escaped throughout ring markup');
  const longRing = C.ring(1000, 2000, 'lg', '1000/2000');
  excludes(longRing, 'data-label-length', 'ring does not expose the rejected length formula input');
  includes(longRing, '<strong>1000/2000</strong>', 'long acceptance label remains complete without clipping');
})();

(function fitRingLabelsDomStep() {
  const previousDocument = globalThis.document;
  const previousGetComputedStyle = globalThis.getComputedStyle;
  const events = [];
  const styleFor = (initial, name) => new Proxy({ ...initial, removeProperty(key) { delete this[key.replace(/-([a-z])/g, (_, c) => c.toUpperCase())]; } }, {
    set(target, key, value) { events.push(['apply', name, key]); target[key] = value; return true; },
  });
  const makeRing = ({ size = 62, text = 'x', preferred = 18, margin = 2 } = {}) => {
    const label = { textContent: text, style: styleFor({}, 'label') };
    const classes = new Set();
    const ring = { style: styleFor({}, 'ring'), classList: {
      add(value) { events.push(['apply', 'class', 'add']); classes.add(value); },
      remove(value) { events.push(['reset', 'class', 'remove']); classes.delete(value); },
      contains(value) { return classes.has(value); },
    }, querySelector(selector) { return selector === 'strong' ? label : null; }, matches() { return true; } };
    ring._values = { size, preferred, margin };
    return ring;
  };
  const fakeDocument = {
    documentElement: {},
    createElement(tag) { return { getContext() { return { font: '', measureText(text) {
      events.push(['measure', text]);
      const font = parseFloat((this.font.match(/([\d.]+)px/) || [])[1]) || 16, advance = [...text].length * font * 0.55;
      return { width: advance, actualBoundingBoxLeft: 0, actualBoundingBoxRight: advance,
        actualBoundingBoxAscent: font * 0.52, actualBoundingBoxDescent: font * 0.2,
        fontBoundingBoxAscent: font * 0.8, fontBoundingBoxDescent: font * 0.2 };
    } }; } }; },
  };
  globalThis.document = fakeDocument;
  globalThis.getComputedStyle = (element) => {
    events.push(['computed', element === fakeDocument.documentElement ? 'root' : element._values ? 'ring' : 'label']);
    if (element === fakeDocument.documentElement) return { getPropertyValue: () => '1' };
    if (element._values) return { width: `${element._values.size}px`, marginBottom: `${element._values.margin}px` };
    return { fontSize: '18px', letterSpacing: '0px', fontStyle: 'normal', fontWeight: '600', fontFamily: 'sans-serif' };
  };
  try {
    const fitting = makeRing({ size: 88, text: 'x' });
    C.fitRingLabels(fitting);
    eq(fitting.querySelector('strong').style.fontSize, undefined, 'fitting label receives no inline font size');

    const reduced = makeRing({ size: 43, text: '12345678' });
    events.length = 0;
    C.fitRingLabels(reduced);
    eq(reduced.querySelector('strong').style.fontSize, '12px', 'outside overprinting label receives its exact planned inline size');
    const reducedFirstWrite = events.findIndex((event) => event[0] === 'apply');
    ok(reducedFirstWrite >= 0, 'fit applies a DOM write');
    ok(events.slice(reducedFirstWrite + 1).every((event) => event[0] !== 'computed' && event[0] !== 'measure'), 'all computed-style and canvas reads precede first plan write');
    const reducedFirst = JSON.stringify({ cls: reduced.classList.contains('ring-label-outside'), style: reduced.style, label: reduced.querySelector('strong').style });
    const inside = makeRing({ size: 62, text: '12345' });
    const insideMeasure = (font) => {
      const width = 5 * font * 0.55;
      const height = font * (0.52 + 0.2);
      const dx = 0;
      const dy = font * 0.14;
      return Math.hypot(Math.abs(dx) + width / 2, Math.abs(dy) + height / 2);
    };
    let expectedInside = null;
    for (let font = Math.floor(18 * 4) / 4; font >= 11; font -= 0.25) {
      if (font < 18 && insideMeasure(font) <= 0.41 * 62 - 1.5) { expectedInside = font; break; }
    }
    C.fitRingLabels(inside);
    eq(expectedInside, 16.25, 'independent stub-metric calculation selects inside fit size');
    eq(inside.querySelector('strong').style.fontSize, `${expectedInside}px`, 'inside reduction writes the exact planned inline size');
    ok(expectedInside < 18, 'inside fixture reduces below preferred size');
    ok(!inside.classList.contains('ring-label-outside'), 'inside-reduced label stays in ring');
    eq(inside.style.marginLeft, undefined, 'inside reduction writes no left margin');
    eq(inside.style.marginRight, undefined, 'inside reduction writes no right margin');
    eq(inside.style.marginBottom, undefined, 'inside reduction writes no bottom margin');

    const first = reducedFirst;
    events.length = 0;
    C.fitRingLabels(reduced);
    const second = JSON.stringify({ cls: reduced.classList.contains('ring-label-outside'), style: reduced.style, label: reduced.querySelector('strong').style });
    eq(second, first, 'second fit run is identical');

    const outside = makeRing({ size: 43, text: 'x'.repeat(30), margin: 2 });
    C.fitRingLabels(outside);
    ok(outside.classList.contains('ring-label-outside'), 'no-fit label moves outside');
    const outsideFont = parseFloat(outside.querySelector('strong').style.fontSize);
    eq(outside.style.marginBottom, `${Math.max(2, Math.ceil(4 + 1.2 * outsideFont))}px`, 'outside label reserves bottom margin');
    const advance = 30 * outsideFont * 0.55;
    eq(outside.style.marginLeft, `${Math.ceil((advance - 43) / 2)}px`, 'wide outside label reserves left side margin');
    eq(outside.style.marginRight, `${Math.ceil((advance - 43) / 2)}px`, 'wide outside label reserves right side margin');
    const narrowOutside = makeRing({ size: 15, text: '1' });
    C.fitRingLabels(narrowOutside);
    ok(narrowOutside.classList.contains('ring-label-outside'), 'narrow outside label receives outside class');
    ok(narrowOutside.style.marginBottom !== undefined, 'narrow outside label receives bottom margin');
    eq(narrowOutside.style.marginLeft, undefined, 'narrow outside label receives no left margin');
    eq(narrowOutside.style.marginRight, undefined, 'narrow outside label receives no right margin');

    const batchInside = makeRing({ size: 62, text: '12345' });
    const batchOutside = makeRing({ size: 15, text: '1' });
    const batchRoot = { matches() { return false; }, querySelectorAll(selector) { return selector === '.ring' ? [batchInside, batchOutside] : []; } };
    events.length = 0;
    C.fitRingLabels(batchRoot);
    const batchFirstApply = events.findIndex((event) => event[0] === 'apply');
    const batchReadIndices = events.map((event, i) => (event[0] === 'computed' || event[0] === 'measure') ? i : -1).filter((i) => i >= 0);
    ok(batchFirstApply >= 0 && batchReadIndices.length > 0 && Math.max(...batchReadIndices) < batchFirstApply, 'batch computes and measures both rings before first apply');
    ok(events.slice(batchFirstApply).every((event) => event[0] !== 'computed' && event[0] !== 'measure'), 'batch performs no reads after first write');
    eq(batchInside.querySelector('strong').style.fontSize, `${expectedInside}px`, 'batch applies planned inside result');
    ok(!batchInside.classList.contains('ring-label-outside'), 'batch inside ring remains inside');
    eq(batchInside.style.marginBottom, undefined, 'batch inside ring writes no bottom margin');
    ok(batchOutside.classList.contains('ring-label-outside'), 'batch applies planned outside placement');
    ok(batchOutside.style.marginBottom !== undefined, 'batch applies planned outside margin');

    outside.querySelector('strong').textContent = 'x';
    C.fitRingLabels(outside);
    ok(!outside.classList.contains('ring-label-outside'), 'fitting label clears outside class');
    for (const key of ['marginBottom', 'marginLeft', 'marginRight']) eq(outside.style[key], undefined, 'fitting label clears ' + key);
    eq(outside.querySelector('strong').style.fontSize, undefined, 'fitting label clears inline font size');
  } finally {
    if (previousDocument === undefined) delete globalThis.document; else globalThis.document = previousDocument;
    if (previousGetComputedStyle === undefined) delete globalThis.getComputedStyle; else globalThis.getComputedStyle = previousGetComputedStyle;
  }
})();

(function preferencesAreAllowlistedOnly() {
  const clean = D.validatePrefs({ tone: 'graphite', tz: 'UTC', mode: 'demo', authority: 'worker', bogus: 'x' });
  eq(clean.tone, 'graphite', 'allowlisted appearance values persist');
  eq(clean.tz, 'UTC', 'allowlisted display timezone persists');
  ok(!('mode' in clean) && !('authority' in clean) && !('bogus' in clean), 'mode/authority/unknown keys are never persisted preferences');
  eq(D.validatePrefs(null).tz, 'System', 'defaults apply when storage is unreadable');
  const tainted = D.validatePrefs({ tone: 'DROP TABLE', rail: 'collapsed<script>' });
  eq(tainted.tone, 'black', 'non-allowlisted values fall back to defaults');
})();

/* ============================= DEMO evaluation context (explicit, same validators) == */

(function demoScenarioMeasuresThroughTheSameContract() {
  const snap = D.validateSnapshot(F.snapshot(), NOW);
  ok(snap.ok, 'the frozen fixture validates through the REAL validation path: ' + (snap.ok ? '' : snap.reason));
  eq(snap.snapshot.populationComplete, true, 'the fixture population is complete (no dropped rows)');
  const demoResources = snap.snapshot.projects.flatMap((p) => p.resources || []);
  for (const r of demoResources) ok(r.resets_at == null || Number.isFinite(Date.parse(r.resets_at)), 'every DEMO reset is null or a valid date');
  const weekly = demoResources.find((r) => r.window_name === 'Weekly');
  ok(weekly && new Date(weekly.resets_at).getUTCDay() === 2, 'the DEMO weekly reset falls on Tuesday');
  const ma = D.missionAcceptance(snap.snapshot.projects, { populationPartial: false, dropped: 0 });
  ok(ma.known, 'DEMO mission acceptance is measured, not refused: ' + (ma.known ? '' : ma.reason));
  eq(ma.accepted, 18, 'the approved scenario accepts 18 tasks');
  eq(ma.declared, 36, 'the approved scenario declares 36 tasks');
  eq(ma.percent, 50, 'the approved scenario reads 50%');
  for (const p of snap.snapshot.projects) {
    const pm = D.projectMission(p);
    ok(pm.known, 'each fixture project measures acceptance through the same contract: ' + p.id + ' — ' + (pm.known ? '' : pm.reason));
    if (pm.known) eq(pm.accepted + '/' + pm.declared, { 'consumer-b': '8/12', 'consumer-a': '6/12', 'consumer-e': '4/12' }[p.id], 'project ring numerator/denominator for ' + p.id);
    ok(p.state !== 'BLOCKED_ON_HUMAN' || D.etaReadings(p) !== undefined, 'state vocabulary intact');
    ok(['IN_PROGRESS', 'ACTIONABLE_WORK_READY', 'BLOCKED_ON_HUMAN'].includes(p.state), 'fixture states stay in vocabulary: ' + p.state);
  }
  /* A blocked task must not pause the whole project while other tasks execute. */
  const withBlocked = snap.snapshot.projects.filter((p) => (p.work.blocked || 0) > 0);
  ok(withBlocked.length > 0, 'the scenario still contains declared founder gates');
  ok(withBlocked.every((p) => p.state === 'IN_PROGRESS'),
    'projects with a blocked task but executing/queued work stay IN_PROGRESS — a task blocker is not a project blocker');
  const overview = P.overview({ snapshot: snap.snapshot, mode: 'demo', prefs: D.validatePrefs(null), state: {}, project: snap.snapshot.projects[0] });
  includes(overview, 'Mission tasks accepted · 18/36', 'DEMO overview shows the measured global acceptance');
  excludes(overview, 'Mission acceptance unmeasured', 'DEMO must not render the REAL refusal label');
})();

/* =================================================================================== */

/* Sequential runner: every control is AWAITED so the deferred fetch/text/stream
   continuations of one control have drained before the next one starts, and a control
   that throws or rejects is recorded as a FAILED rule instead of aborting the file
   before the remaining rules can run. The verdict — and the process exit status — is
   printed exactly once by the shared fragment above, AFTER the bounded event-loop
   boundary has accounted any uncaught/rejected control work (the fragment is the same
   code the counterexample regression exercises through MC_ORACLE_SELF_TEST). */
runSuite(CONTROLS, 'MISSION CONTROL ORACLES').catch((err) => {
  console.error('FAIL: the oracle runner itself crashed: ' +
    (err && err.stack ? err.stack : err));
  process.exit(1);
});
